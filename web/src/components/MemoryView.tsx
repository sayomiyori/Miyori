"use client";

import React, { useState } from "react";
import { Brain, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { MemoryItem, ProjectItem } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

interface MemoryViewProps {
  memories: MemoryItem[];
  projects: ProjectItem[];
  onRefresh: () => Promise<void>;
}

export function MemoryView({ memories, projects, onRefresh }: MemoryViewProps) {
  const lang = usePrefsStore((s) => s.lang);
  const ru = lang !== "en";
  const [content, setContent] = useState("");
  const [scope, setScope] = useState("global");

  const add = async () => {
    if (!content.trim()) return;
    try {
      await api.addMemory({ content: content.trim(), scope });
      setContent("");
      await onRefresh();
      toast.success(ru ? "Запись добавлена в Память" : "Memory saved");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const toggle = async (m: MemoryItem) => {
    try {
      await api.updateMemory(m.id, { enabled: !m.enabled });
      await onRefresh();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const drop = async (mid: string) => {
    try {
      await api.deleteMemory(mid);
      await onRefresh();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-[var(--bg)] p-4 sm:p-6">
      <div className="mx-auto max-w-4xl space-y-6">
        <div>
          <h1 className="text-xl font-semibold text-[var(--text)]">
            {ru ? "Явная память аккаунта" : "Explicit Memory"}
          </h1>
          <p className="text-sm text-[var(--muted)]">
            {ru
              ? "Каждый активный факт прозрачно передаётся агенту и отображается под ответом («Память (N)»). Никаких скрытых сокращений и строгий контекст 512K."
              : "Every enabled memory item is transparently injected and reported under replies. Zero hidden truncation."}
          </p>
        </div>

        <div className="miyori-card flex flex-col gap-3 border border-[var(--border)] bg-[var(--surface)] p-4 sm:flex-row">
          <input
            aria-label={ru ? "Факт или правило памяти" : "Memory fact or rule"}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder={
              ru
                ? "Факт или правило (например: Не менять боевую базу 1С без подтверждения)"
                : "Fact or rule to remember (e.g. Never execute writes on 1C production DB)"
            }
            className="flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
          />
          <select
            aria-label={ru ? "Область памяти" : "Memory scope"}
            value={scope}
            onChange={(e) => setScope(e.target.value)}
            className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text)]"
          >
            <option value="global">{ru ? "Общая (все чаты)" : "Global"}</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {ru ? "Проект" : "Project"}: {p.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!content.trim()}
            onClick={add}
            className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-45"
          >
            <Plus className="h-4 w-4" />
            <span>{ru ? "Добавить" : "Add"}</span>
          </button>
        </div>

        <div className="space-y-2">
          {memories.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-[var(--border)] p-8 text-center text-sm text-[var(--muted)]">
              <Brain className="mx-auto mb-2 h-6 w-6 opacity-50" />
              {ru ? "Сохранённых фактов пока нет" : "No saved memories"}
            </div>
          ) : (
            memories.map((m) => (
              <div
                key={m.id}
                className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 font-mono text-xs text-[var(--muted)]">
                    <span className="rounded bg-[var(--accent-soft)] px-1.5 py-0.5 text-[var(--accent)]">
                      {m.scope}
                    </span>
                    <span>{m.enabled ? (ru ? "активно" : "active") : ru ? "на паузе" : "paused"}</span>
                  </div>
                  <p className={`mt-1 text-sm ${m.enabled ? "text-[var(--text)]" : "text-[var(--muted)] line-through"}`}>
                    {m.content}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => toggle(m)}
                    className="cursor-pointer rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
                  >
                    {m.enabled ? (ru ? "Пауза" : "Pause") : ru ? "Включить" : "Enable"}
                  </button>
                  <button
                    type="button"
                    aria-label="Delete memory"
                    onClick={() => drop(m.id)}
                    className="cursor-pointer rounded p-1.5 text-[var(--muted)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
