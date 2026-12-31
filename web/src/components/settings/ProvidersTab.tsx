"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { useShallow } from "zustand/react/shallow";
import { api } from "@/lib/api";
import type { ModelCard, ProviderItem, ProviderPreset } from "@/lib/types";
import { extractSyncablePrefs, usePrefsStore } from "@/store/prefs";

interface ProvidersTabProps {
  isAdmin: boolean;
  models: ModelCard[];
  onRefreshModels: () => Promise<void>;
}

export function ProvidersTab({ isAdmin, models, onRefreshModels }: ProvidersTabProps) {
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      useOrchestrator: s.useOrchestrator,
      orchestratorModel: s.orchestratorModel,
      agentMode: s.agentMode,
      setPref: s.setPref,
      patchPrefs: s.patchPrefs,
    })),
  );
  const ru = prefs.lang !== "en";

  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [presets, setPresets] = useState<Record<string, ProviderPreset>>({});
  const [provKind, setProvKind] = useState("openai");
  const [provLabel, setProvLabel] = useState("OpenAI");
  const [provBase, setProvBase] = useState("https://api.openai.com/v1");
  const [provProtocol, setProvProtocol] = useState<"openai" | "anthropic">("openai");
  const [provKey, setProvKey] = useState("");
  const [provModelsText, setProvModelsText] = useState("gpt-5.4, gpt-5.4-mini");
  const [provBusy, setProvBusy] = useState(false);
  const [testingPid, setTestingPid] = useState("");
  const [reviewModel, setReviewModel] = useState("");
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadProviders = useCallback(async () => {
    try {
      const res = await api.getProviders();
      if (!mountedRef.current) return;
      setProviders(res.providers || []);
      setPresets(res.presets || {});
      setReviewModel(res.review_model || "");
      const st = usePrefsStore.getState();
      const nextModel = res.orchestrator_model || st.orchestratorModel;
      const nextEnabled = Boolean(res.orchestrator_enabled);
      const nextReview = res.review_model || "";
      const patch: Partial<ReturnType<typeof extractSyncablePrefs>> = {};
      if (nextModel !== st.orchestratorModel) patch.orchestratorModel = nextModel;
      if (st.agentMode !== "auto_review") {
        if (nextEnabled !== st.useOrchestrator) patch.useOrchestrator = nextEnabled;
        if (nextEnabled && st.agentMode === "direct") {
          patch.agentMode = "orchestrator";
        } else if (!nextEnabled && st.agentMode === "orchestrator") {
          patch.agentMode = "direct";
        }
      } else if (!nextEnabled && st.useOrchestrator) {
        patch.useOrchestrator = false;
      }
      if (nextReview !== st.reviewModel) patch.reviewModel = nextReview;
      if (Object.keys(patch).length > 0) st.patchPrefs(patch);
    } catch {
      // ignore if unauthorized
    }
  }, []);

  useEffect(() => {
    void loadProviders();
  }, [loadProviders]);

  const applyProviderPreset = (kind: string) => {
    const p = presets[kind];
    setProvKind(kind);
    if (p) {
      setProvLabel(p.label);
      setProvBase(p.base);
      setProvProtocol(p.protocol);
      setProvModelsText((p.models || []).join(", "));
    } else {
      setProvLabel(kind === "custom" ? "Custom API" : kind);
      setProvBase("");
      setProvProtocol("openai");
      setProvModelsText("");
    }
  };

  const handleSaveProvider = async () => {
    if (!provBase.trim()) {
      toast.error(ru ? "Укажите Base URL" : "Base URL required");
      return;
    }
    setProvBusy(true);
    try {
      await api.saveProvider({
        kind: provKind,
        label: provLabel.trim() || provKind,
        base: provBase.trim(),
        protocol: provProtocol,
        api_key: provKey.trim(),
        models: provModelsText,
      });
      setProvKey("");
      toast.success(ru ? "Провайдер сохранён" : "Provider saved");
      await loadProviders();
      await onRefreshModels();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setProvBusy(false);
    }
  };

  const handleTestProvider = async (pid: string) => {
    setTestingPid(pid);
    try {
      const res = await api.testProvider(pid);
      if (res.ok) {
        toast.success(
          ru
            ? `Подключение OK · найдено моделей: ${res.models?.length || 0}`
            : `Connected OK · ${res.models?.length || 0} models`,
        );
        await loadProviders();
        await onRefreshModels();
      } else {
        toast.error(res.error || (ru ? "Ошибка проверки API" : "API check failed"));
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setTestingPid("");
    }
  };

  const handleDeleteProvider = async (pid: string) => {
    if (typeof window !== "undefined" && !window.confirm(ru ? "Удалить этого API-провайдера?" : "Remove this API provider?")) {
      return;
    }
    try {
      await api.deleteProvider(pid);
      toast.success(ru ? "Провайдер удалён" : "Provider removed");
      await loadProviders();
      await onRefreshModels();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const handleToggleOrchestrator = async (enabled: boolean, modelOverride?: string) => {
    if (!isAdmin) return;
    const targetModel = (modelOverride !== undefined ? modelOverride : prefs.orchestratorModel).trim();
    try {
      const res = await api.setOrchestrator(targetModel, enabled && Boolean(targetModel));
      prefs.patchPrefs({
        orchestratorModel: res.model,
        useOrchestrator: res.enabled,
        agentMode: res.enabled ? "orchestrator" : prefs.agentMode === "orchestrator" ? "direct" : prefs.agentMode,
      });
      toast.success(
        res.enabled
          ? ru
            ? `Оркестратор включён: ${res.model}`
            : `Orchestrator enabled: ${res.model}`
          : ru
            ? "Оркестратор выключен (прямой путь GPU 0)"
            : "Orchestrator disabled (direct GPU 0 path)",
      );
      await onRefreshModels();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSetReviewModel = async (model: string) => {
    if (!isAdmin) return;
    try {
      const res = await api.setReviewModel(model);
      setReviewModel(res.model || "");
      prefs.setPref("reviewModel", res.model || "");
      toast.success(
        res.model
          ? ru
            ? `Модель для ревью (ask_model): ${res.model}`
            : `Review model (ask_model): ${res.model}`
          : ru
            ? "Внешняя модель для ревью отключена"
            : "External review model cleared",
      );
      await onRefreshModels();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const apiOrAllModels = models.filter((m) => m.id.startsWith("api:") || m.backend !== "external");

  return (
    <div className="space-y-5">
      <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-semibold text-[var(--text)]">
              {ru ? "Модель-оркестратор по API" : "External API Orchestrator"}
            </div>
            <p className="text-xs text-[var(--text-2)]">
              {ru
                ? "Когда оркестратор включён, выбранная API-модель планирует сложные задачи и при необходимости вызывает локального воркера GPU 0."
                : "When enabled, this API model plans tasks and delegates subtasks to local GPU 0."}
            </p>
          </div>
          <label
            className={`flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium ${
              isAdmin ? "cursor-pointer" : "cursor-not-allowed opacity-60"
            }`}
          >
            <input
              type="checkbox"
              disabled={!isAdmin}
              checked={prefs.useOrchestrator}
              onChange={(e) => void handleToggleOrchestrator(e.target.checked)}
              className="accent-[var(--accent)]"
            />
            <span>{prefs.useOrchestrator ? (ru ? "Включён" : "Enabled") : ru ? "Выключен" : "Disabled"}</span>
          </label>
        </div>

        <div className="mt-3 flex flex-wrap gap-2">
          <select
            aria-label={ru ? "Модель-оркестратор" : "Orchestrator model"}
            disabled={!isAdmin}
            value={prefs.orchestratorModel}
            onChange={(e) => void handleToggleOrchestrator(true, e.target.value)}
            className="min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-60"
          >
            <option value="">{ru ? "— Выберите модель-оркестратор —" : "— Select orchestrator model —"}</option>
            {apiOrAllModels.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label} ({m.id})
              </option>
            ))}
          </select>
        </div>

        <div className="mt-3 border-t border-[var(--accent-border)] pt-3">
          <div className="text-xs font-medium text-[var(--text)]">
            {ru ? "Резервная модель ревью (ask_model · T-3.6)" : "Review lane model (ask_model · T-3.6)"}
          </div>
          <p className="mt-0.5 text-[11px] text-[var(--text-2)]">
            {ru
              ? "Используется при вызове `ask_model(model=\"review\")` или `qwen4-review`. Без настройки возвращается явная ошибка."
              : "Used when `ask_model(model=\"review\")` or `qwen4-review` is called. Explicit error if unconfigured."}
          </p>
          <select
            aria-label={ru ? "Модель для ревью" : "Review model"}
            disabled={!isAdmin}
            value={reviewModel}
            onChange={(e) => void handleSetReviewModel(e.target.value)}
            className="mt-2 w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-60"
          >
            <option value="">{ru ? "— Не выбрана (явная ошибка) —" : "— Unconfigured (explicit error) —"}</option>
            {apiOrAllModels.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label} ({m.id})
              </option>
            ))}
          </select>
        </div>
      </div>

      {isAdmin && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!provBusy && provBase.trim()) void handleSaveProvider();
          }}
          className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4"
        >
          <div className="text-xs font-medium text-[var(--muted)]">
            {ru ? "Подключить нового API-провайдера" : "Connect External API Provider"}
          </div>

          <div className="flex flex-wrap gap-1.5">
            {(Object.keys(presets).length > 0
              ? Object.keys(presets)
              : ["opencode", "opencode-go", "openai", "anthropic", "gemini", "openrouter", "deepseek", "groq", "xai", "mistral", "together", "fireworks", "perplexity", "qwen", "zhipu", "ollama", "custom"]
            ).map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => applyProviderPreset(k)}
                className={`cursor-pointer rounded-lg border px-2.5 py-1 text-xs font-medium ${
                  provKind === k
                    ? "border-[var(--accent)] bg-[var(--surface)] text-[var(--accent)]"
                    : "border-[var(--border)] text-[var(--text-2)]"
                }`}
              >
                {presets[k]?.label || k}
              </button>
            ))}
          </div>
          {(provKind === "opencode" || provKind === "opencode-go") && (
            <p className="text-[11px] text-[var(--muted)]">
              {ru
                ? "OpenCode Zen / Go: вставьте API-ключ из консоли OpenCode, нажмите «Сохранить» и затем «Проверить», чтобы загрузить доступные модели."
                : "OpenCode Zen / Go: paste your OpenCode API key, click Save and Test to fetch live models."}
            </p>
          )}

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <input
              aria-label={ru ? "Название API-провайдера" : "Provider label"}
              value={provLabel}
              onChange={(e) => setProvLabel(e.target.value)}
              placeholder={ru ? "Название (например: OpenAI Prod)" : "Label (e.g. OpenAI Prod)"}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
            />
            <select
              aria-label={ru ? "Протокол API-провайдера" : "Provider API protocol"}
              value={provProtocol}
              onChange={(e) => setProvProtocol(e.target.value as "openai" | "anthropic")}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
            >
              <option value="openai">OpenAI-compatible (/v1/chat/completions)</option>
              <option value="anthropic">Anthropic Claude (/v1/messages)</option>
            </select>
            <input
              aria-label="Provider Base URL"
              value={provBase}
              onChange={(e) => setProvBase(e.target.value)}
              placeholder="https://api.openai.com/v1"
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs"
            />
            <input
              aria-label={ru ? "API-ключ провайдера" : "Provider API Key"}
              type="password"
              autoComplete="off"
              value={provKey}
              onChange={(e) => setProvKey(e.target.value)}
              placeholder={ru ? "API-ключ (sk-...)" : "API Key (sk-...)"}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs"
            />
          </div>

          <input
            aria-label={ru ? "Список моделей провайдера" : "Provider models"}
            value={provModelsText}
            onChange={(e) => setProvModelsText(e.target.value)}
            placeholder={ru ? "Модели через запятую (или загрузите кнопкой «Проверить»)" : "Models comma-separated..."}
            className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs"
          />

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={provBusy || !provBase.trim()}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45"
            >
              {provBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
              <span>{ru ? "Сохранить провайдера" : "Save provider"}</span>
            </button>
          </div>
        </form>
      )}

      {!isAdmin && (
        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3 text-xs text-[var(--muted)]">
          {ru
            ? "Внешние API-ключи и глобальный оркестратор настраиваются администратором."
            : "External API keys and global orchestrator routing are managed by admins."}
        </div>
      )}

      <div className="space-y-2">
        {providers.length === 0 ? (
          <div className="rounded-xl border border-dashed border-[var(--border)] p-4 text-center text-xs text-[var(--muted)]">
            {ru
              ? "Внешние API пока не добавлены. Ключи хранятся только на сервере (0600) и маскируются."
              : "No external APIs configured yet. Keys are stored server-side only."}
          </div>
        ) : (
          providers.map((p) => (
            <div
              key={p.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3 text-xs"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 font-medium text-[var(--text)]">
                  <span>{p.label}</span>
                  <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--muted)]">
                    {p.protocol}
                  </span>
                  {p.masked_key && (
                    <span className="rounded bg-[var(--accent-soft)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--accent)]">
                      {p.masked_key}
                    </span>
                  )}
                </div>
                <div className="mt-0.5 truncate font-mono text-[11px] text-[var(--muted)]">{p.base}</div>
              </div>
              {isAdmin && (
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={testingPid === p.id}
                    onClick={() => void handleTestProvider(p.id)}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 font-medium text-[var(--text)] hover:border-[var(--accent)]"
                  >
                    {testingPid === p.id && <Loader2 className="h-3 w-3 animate-spin" />}
                    <span>{ru ? "Проверить" : "Test"}</span>
                  </button>
                  <button
                    type="button"
                    aria-label={ru ? `Удалить провайдера ${p.label}` : `Delete provider ${p.label}`}
                    onClick={() => void handleDeleteProvider(p.id)}
                    className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}
