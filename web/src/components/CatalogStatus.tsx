"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api } from "@/lib/api";
import { catalogStageLabel } from "@/lib/i18n";
import type { CatalogReply } from "@/lib/types";

export function CatalogStatus({ model, url, ru }: { model: string; url: string; ru: boolean }) {
  const [status, setStatus] = useState<Awaited<ReturnType<typeof api.eisStatus>>>();
  const [busy, setBusy] = useState(false);
  const current = useRef<AbortController | null>(null);
  const probe = useCallback(async () => {
    current.current?.abort();
    const ac = new AbortController();
    current.current = ac;
    setBusy(true);
    try {
      const result = await api.eisStatus(model, ac.signal);
      if (!ac.signal.aborted) setStatus(result);
    } catch {
      if (!ac.signal.aborted) setStatus(undefined);
    } finally {
      if (!ac.signal.aborted) setBusy(false);
    }
  }, [model]);
  useEffect(() => {
    void probe();
    const refresh = () => { if (!document.hidden) void probe(); };
    const timer = window.setInterval(refresh, 20000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      current.current?.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [probe]);
  return (
    <div className="mb-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-xs text-[var(--text-2)]">
      <div role="status" className="flex flex-wrap gap-x-3 gap-y-1">
        {([[ru ? "Модель" : "Model", status?.model], [ru ? "Обработка фото" : "Photo processing", status?.photos]] as const).map(([label, ready]) => (
          <span key={label} className={ready === false ? "font-medium text-[var(--danger)]" : ""}>
            {label} {ready == null ? (ru ? "— нет данных" : "unknown") : ready ? (ru ? "доступна" : "available") : (ru ? "недоступна" : "unavailable")}
          </span>
        ))}
      </div>
      {/^https?:\/\//i.test(url.trim()) && (
        <a
          className="inline-flex items-center gap-1 font-medium text-[var(--accent)] hover:text-[var(--accent-hover)]"
          href={url.trim()}
          target="_blank"
          rel="noopener noreferrer"
        >
          {ru ? "Открыть каталог" : "Open catalog"}
        </a>
      )}
      <button type="button" className="ml-auto grid h-8 w-8 place-items-center rounded-lg hover:bg-[var(--surface-2)]"
        aria-label={ru ? "Проверить сервисы" : "Check services"} disabled={busy} onClick={() => void probe()}>
        <RefreshCw className={`h-3.5 w-3.5 ${busy ? "motion-safe:animate-spin" : ""}`} />
      </button>
    </div>
  );
}

export function CatalogFilters({ result, ru }: { result: CatalogReply; ru: boolean }) {
  const f = result.filters;
  if (!f) return null;
  const labels = [
    f.city && (f.city === "simferopol" ? (ru ? "Симферополь" : "Simferopol") : (ru ? "Севастополь" : "Sevastopol")),
    f.model, f.oz && `${f.oz} oz`,
    f.max_rub && `${ru ? "до" : "up to"} ${f.max_rub.toLocaleString(ru ? "ru-RU" : "en-US")} ₽`,
    f.weight_kg && `${f.weight_kg} ${ru ? "кг" : "kg"}`,
    f.usage === "bag" && (ru ? "для мешка" : "punching bag"),
  ].filter(Boolean);
  return (
    <div className="flex flex-wrap items-center gap-1.5 px-1 text-xs text-[var(--text-2)]">
      <span>{ru ? "Фильтры" : "Filters"} ({result.extractor === "model" ? "LLM" : ru ? "правила" : "rules"})</span>
      {labels.map((v) => <span className="rounded-md bg-[var(--surface-2)] px-2 py-1" key={String(v)}>{v}</span>)}
    </div>
  );
}

export function RequestStage({ traceId, stage, ru }: { traceId: string; stage?: string; ru: boolean }) {
  const label = catalogStageLabel(stage, ru);
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-xs text-[var(--text-2)]">
      {label && <span role="status" className="font-medium">{label}</span>}
      <span className="min-w-0 break-all">{ru ? "ID запроса" : "Request ID"} <code className="select-all text-[11px]">{traceId}</code></span>
    </div>
  );
}
